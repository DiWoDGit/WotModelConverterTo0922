package
{
   import flash.utils.Dictionary;
   import net.wg.gui.lobby.techtree.controls.NameAndXpField;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol173")]
   public dynamic class NationNodeNameAndXp extends NameAndXpField
   {
      
      public var __setPropDict:Dictionary = new Dictionary(true);
      
      public function NationNodeNameAndXp()
      {
         addFrameScript(0,this.frame1,1,this.frame2,2,this.frame3,3,this.frame4,4,this.frame5,5,this.frame6,6,this.frame7);
         super();
      }
      
      internal function __setProp_xpIcon_NationNodeNameAndXp_xpIcon_0() : *
      {
         if(this.__setPropDict[xpIcon] == undefined || int(this.__setPropDict[xpIcon]) != 1)
         {
            this.__setPropDict[xpIcon] = 1;
            try
            {
               xpIcon["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            xpIcon.UIID = 19529729;
            xpIcon.enabled = true;
            xpIcon.enableInitCallback = false;
            xpIcon.type = "cost";
            xpIcon.visible = true;
            try
            {
               xpIcon["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_xpIcon_NationNodeNameAndXp_xpIcon0_2() : *
      {
         if(this.__setPropDict[xpIcon] == undefined || int(this.__setPropDict[xpIcon]) != 3)
         {
            this.__setPropDict[xpIcon] = 3;
            try
            {
               xpIcon["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            xpIcon.UIID = 19529730;
            xpIcon.enabled = true;
            xpIcon.enableInitCallback = false;
            xpIcon.type = "earned";
            xpIcon.visible = true;
            try
            {
               xpIcon["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_xpIcon_NationNodeNameAndXp_xpIcon1_4() : *
      {
         if(this.__setPropDict[xpIcon] == undefined || int(this.__setPropDict[xpIcon]) != 5)
         {
            this.__setPropDict[xpIcon] = 5;
            try
            {
               xpIcon["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            xpIcon.UIID = 19529731;
            xpIcon.enabled = true;
            xpIcon.enableInitCallback = false;
            xpIcon.type = "elite";
            xpIcon.visible = true;
            try
            {
               xpIcon["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_xpIcon_NationNodeNameAndXp_xpIcon2_5() : *
      {
         if(this.__setPropDict[xpIcon] == undefined || int(this.__setPropDict[xpIcon]) != 6)
         {
            this.__setPropDict[xpIcon] = 6;
            try
            {
               xpIcon["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            xpIcon.UIID = 19529732;
            xpIcon.enabled = true;
            xpIcon.enableInitCallback = false;
            xpIcon.type = "earned";
            xpIcon.visible = true;
            try
            {
               xpIcon["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function __setProp_xpIcon_NationNodeNameAndXp_xpIcon3_6() : *
      {
         if(this.__setPropDict[xpIcon] == undefined || int(this.__setPropDict[xpIcon]) != 7)
         {
            this.__setPropDict[xpIcon] = 7;
            try
            {
               xpIcon["componentInspectorSetting"] = true;
            }
            catch(e:Error)
            {
            }
            xpIcon.UIID = 19529733;
            xpIcon.enabled = true;
            xpIcon.enableInitCallback = false;
            xpIcon.type = "elite";
            xpIcon.visible = true;
            try
            {
               xpIcon["componentInspectorSetting"] = false;
            }
            catch(e:Error)
            {
            }
         }
      }
      
      internal function frame1() : *
      {
         this.__setProp_xpIcon_NationNodeNameAndXp_xpIcon_0();
         stop();
      }
      
      internal function frame2() : *
      {
         stop();
      }
      
      internal function frame3() : *
      {
         this.__setProp_xpIcon_NationNodeNameAndXp_xpIcon0_2();
         stop();
      }
      
      internal function frame4() : *
      {
         stop();
      }
      
      internal function frame5() : *
      {
         this.__setProp_xpIcon_NationNodeNameAndXp_xpIcon1_4();
         stop();
      }
      
      internal function frame6() : *
      {
         this.__setProp_xpIcon_NationNodeNameAndXp_xpIcon2_5();
         stop();
      }
      
      internal function frame7() : *
      {
         this.__setProp_xpIcon_NationNodeNameAndXp_xpIcon3_6();
         stop();
      }
   }
}

