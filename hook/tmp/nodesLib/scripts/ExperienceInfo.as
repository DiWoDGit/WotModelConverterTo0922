package
{
   import net.wg.gui.lobby.techtree.controls.ExperienceInformation;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol203")]
   public dynamic class ExperienceInfo extends ExperienceInformation
   {
      
      public var __id0_:XPIcon;
      
      public var __id1_:XPIcon;
      
      public function ExperienceInfo()
      {
         super();
         this.__setProp___id0__ExperienceInfo__local();
         this.__setProp_vehXPInTotalIcon_ExperienceInfo_vehXPInTotalIcon_0();
         this.__setProp___id1__ExperienceInfo__local();
         this.__setProp_vehXPIcon_ExperienceInfo_vehXPIcon_0();
         this.__setProp_haveNotFreeXp_ExperienceInfo_haveNotFreeXp_0();
      }
      
      internal function __setProp___id0__ExperienceInfo__local() : *
      {
         try
         {
            this.__id0_["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         this.__id0_.UIID = 4294967295;
         this.__id0_.enabled = true;
         this.__id0_.enableInitCallback = false;
         this.__id0_.type = "free";
         this.__id0_.visible = true;
         try
         {
            this.__id0_["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_vehXPInTotalIcon_ExperienceInfo_vehXPInTotalIcon_0() : *
      {
         try
         {
            vehXPInTotalIcon["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         vehXPInTotalIcon.UIID = 19529742;
         vehXPInTotalIcon.enabled = true;
         vehXPInTotalIcon.enableInitCallback = false;
         vehXPInTotalIcon.type = "earned";
         vehXPInTotalIcon.visible = true;
         try
         {
            vehXPInTotalIcon["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp___id1__ExperienceInfo__local() : *
      {
         try
         {
            this.__id1_["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         this.__id1_.UIID = 4294967295;
         this.__id1_.enabled = true;
         this.__id1_.enableInitCallback = false;
         this.__id1_.type = "free";
         this.__id1_.visible = true;
         try
         {
            this.__id1_["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_vehXPIcon_ExperienceInfo_vehXPIcon_0() : *
      {
         try
         {
            vehXPIcon["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         vehXPIcon.UIID = 19529741;
         vehXPIcon.enabled = true;
         vehXPIcon.enableInitCallback = false;
         vehXPIcon.type = "earned";
         vehXPIcon.visible = true;
         try
         {
            vehXPIcon["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_haveNotFreeXp_ExperienceInfo_haveNotFreeXp_0() : *
      {
         try
         {
            haveNotFreeXp["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         haveNotFreeXp.UIID = 19529740;
         haveNotFreeXp.enabled = true;
         haveNotFreeXp.enableInitCallback = false;
         haveNotFreeXp.icoType = "empty";
         haveNotFreeXp.state = "resIcoForTechTree";
         haveNotFreeXp.visible = true;
         try
         {
            haveNotFreeXp["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
   }
}

